import os
import logging
import io
import asyncio
from typing import Dict, Optional
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputFile
from telegram.ext import (
    Application, 
    CommandHandler, 
    MessageHandler, 
    CallbackQueryHandler, 
    filters, 
    ContextTypes
)
from PIL import Image
import dotenv
import aiohttp

# Load environment variables
dotenv.load_dotenv()

# Configure logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Constants
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB (Telegram limit)
SUPPORTED_INPUT_FORMATS = ['PNG', 'JPG', 'JPEG', 'WEBP', 'BMP', 'GIF', 'ICO', 'TIFF', 'HEIC']
SUPPORTED_OUTPUT_FORMATS = {
    'PNG': '📸 PNG (Lossless, supports transparency)',
    'JPG': '🖼️ JPEG (Lossy, small size, photos)',
    'WEBP': '🌐 WebP (Modern, good compression)',
    'BMP': '🖨️ BMP (Uncompressed, high quality)',
    'GIF': '🎬 GIF (Supports animation)',
    'ICO': '🖥️ ICO (Windows icons)',
    'TIFF': '📷 TIFF (Professional quality)',
    'PDF': '📄 PDF (Document format)'
}

# Store user data temporarily
user_data: Dict[int, Dict] = {}

# In-memory rate limiting (simple implementation)
user_requests: Dict[int, int] = {}
RATE_LIMIT = 10  # requests per minute

class ImageConverterBot:
    def __init__(self):
        self.token = os.getenv('TELEGRAM_TOKEN')
        if not self.token:
            raise ValueError("TELEGRAM_TOKEN environment variable is not set!")
        
        self.port = int(os.getenv('PORT', 8080))
        self.app = Application.builder().token(self.token).build()
        self.setup_handlers()

    def setup_handlers(self):
        """Setup all bot handlers."""
        # Command handlers
        self.app.add_handler(CommandHandler("start", self.start_command))
        self.app.add_handler(CommandHandler("help", self.help_command))
        self.app.add_handler(CommandHandler("about", self.about_command))
        self.app.add_handler(CommandHandler("cancel", self.cancel_command))
        
        # Message handlers
        self.app.add_handler(MessageHandler(
            filters.PHOTO | filters.Document.IMAGE, 
            self.handle_image
        ))
        
        # Callback handler for format selection
        self.app.add_handler(CallbackQueryHandler(
            self.handle_format_selection, 
            pattern="^convert_"
        ))
        
        # Callback handler for back button
        self.app.add_handler(CallbackQueryHandler(
            self.handle_back_button,
            pattern="^back$"
        ))
        
        # Error handler
        self.app.add_error_handler(self.error_handler)

    async def start_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle /start command."""
        user = update.effective_user
        welcome_text = (
            f"🎨 Welcome {user.first_name}!\n\n"
            "I'm an advanced Image Converter Bot that can transform your images into multiple formats.\n\n"
            "📤 **How to use:**\n"
            "1️⃣ Send me any image (as photo or document)\n"
            "2️⃣ Choose your desired output format from the buttons\n"
            "3️⃣ I'll convert and send it back instantly!\n\n"
            "✅ **Supported formats:** PNG, JPG, WEBP, BMP, GIF, ICO, TIFF, PDF\n"
            "💾 I preserve original quality and handle animations\n"
            "⚡ Processing is fast and reliable\n\n"
            "Send an image to get started! 🚀"
        )
        
        # Create inline keyboard with quick actions
        keyboard = [
            [InlineKeyboardButton("📖 Help", callback_data="help")],
            [InlineKeyboardButton("ℹ️ About", callback_data="about")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        await update.message.reply_text(
            welcome_text,
            reply_markup=reply_markup,
            parse_mode='Markdown'
        )

    async def help_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle /help command."""
        help_text = (
            "📖 **Image Converter Bot - Help Guide**\n\n"
            "**🔄 How to Convert:**\n"
            "1. Send an image (photo or document)\n"
            "2. Click on your desired format button\n"
            "3. Wait for the converted image\n\n"
            "**🎯 Supported Output Formats:**\n" +
            "\n".join([f"• {desc}" for fmt, desc in SUPPORTED_OUTPUT_FORMATS.items()]) +
            "\n\n**📌 Tips:**\n"
            "• Send as 'Document' for best quality\n"
            "• I support animated GIFs\n"
            "• I handle transparent images (PNG, WEBP)\n"
            "• Maximum file size: 50MB\n\n"
            "**🔧 Commands:**\n"
            "/start - Start the bot\n"
            "/help - Show this help\n"
            "/about - About the bot\n"
            "/cancel - Cancel current operation"
        )
        
        await update.message.reply_text(help_text, parse_mode='Markdown')

    async def about_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle /about command."""
        about_text = (
            "ℹ️ **About Image Converter Bot**\n\n"
            "**Version:** 2.0.0\n"
            "**Created for:** @imageconverter08bot\n\n"
            "**Features:**\n"
            "• Convert between 8 image formats\n"
            "• High-quality output\n"
            "• Animation support\n"
            "• Transparency preservation\n"
            "• Fast processing\n"
            "• No file storage (privacy focused)\n\n"
            "**Technology:**\n"
            "• Python 3.11+\n"
            "• python-telegram-bot 20.7\n"
            "• Pillow (PIL) for image processing\n\n"
            "**Deployment:**\n"
            "• Hosted on Railway\n"
            "• Version control via GitHub\n"
            "• 24/7 availability\n\n"
            "Made with ❤️ for the Telegram community"
        )
        
        await update.message.reply_text(about_text, parse_mode='Markdown')

    async def cancel_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle /cancel command."""
        user_id = update.effective_user.id
        if user_id in user_data:
            del user_data[user_id]
            await update.message.reply_text("✅ Operation cancelled. Your data has been cleared.")
        else:
            await update.message.reply_text("ℹ️ No active operation to cancel.")

    async def handle_image(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle incoming images."""
        user_id = update.effective_user.id
        
        # Rate limiting check
        if not self.check_rate_limit(user_id):
            await update.message.reply_text(
                "⏳ You're sending too many requests. Please wait a moment before trying again."
            )
            return
        
        try:
            # Get file
            if update.message.photo:
                file = await update.message.photo[-1].get_file()
                file_name = f"image_{user_id}.jpg"
            elif update.message.document:
                file = await update.message.document.get_file()
                file_name = update.message.document.file_name or f"image_{user_id}"
            else:
                await update.message.reply_text("❌ Please send a valid image file.")
                return
            
            # Check file size
            if file.file_size > MAX_FILE_SIZE:
                await update.message.reply_text(
                    f"❌ File too large! Maximum size is {MAX_FILE_SIZE // (1024*1024)}MB."
                )
                return
            
            # Download image
            processing_msg = await update.message.reply_text("⏳ Processing your image...")
            
            image_bytes = await file.download_as_bytearray()
            
            # Validate image
            try:
                Image.open(io.BytesIO(image_bytes))
            except Exception:
                await processing_msg.edit_text("❌ Invalid image format. Please send a supported image.")
                return
            
            # Store in user data
            user_data[user_id] = {
                'image_bytes': image_bytes,
                'file_name': file_name
            }
            
            # Create format selection keyboard
            keyboard = self.create_format_keyboard()
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            await processing_msg.edit_text(
                "📸 **Image received!**\n\n"
                "Choose your desired output format:",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
            
        except Exception as e:
            logger.error(f"Error handling image: {e}")
            await update.message.reply_text(
                "❌ Failed to process your image. Please try again with a different image."
            )

    def create_format_keyboard(self):
        """Create inline keyboard with format options."""
        keyboard = []
        row = []
        for format_name, description in SUPPORTED_OUTPUT_FORMATS.items():
            # Use emoji from description
            emoji = description.split(' ')[0]
            button_text = f"{emoji} {format_name}"
            row.append(InlineKeyboardButton(button_text, callback_data=f"convert_{format_name.lower()}"))
            if len(row) == 4:  # 4 buttons per row
                keyboard.append(row)
                row = []
        if row:
            keyboard.append(row)
        
        # Add cancel button at the bottom
        keyboard.append([InlineKeyboardButton("❌ Cancel", callback_data="cancel")])
        
        return keyboard

    async def handle_format_selection(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle format selection callback."""
        query = update.callback_query
        await query.answer()
        
        user_id = update.effective_user.id
        format_choice = query.data.replace("convert_", "").upper()
        
        # Check if user has image
        if user_id not in user_data:
            await query.edit_message_text(
                "❌ No image found. Please send me an image first!"
            )
            return
        
        try:
            # Update status
            await query.edit_message_text(
                f"🔄 Converting to **{format_choice}**...\n"
                "Please wait, this may take a few seconds.",
                parse_mode='Markdown'
            )
            
            # Get image data
            image_data = user_data[user_id]
            image_bytes = image_data['image_bytes']
            original_filename = image_data['file_name']
            
            # Process and convert
            result_bytes, output_filename = await self.convert_image(
                image_bytes, 
                format_choice,
                original_filename
            )
            
            # Send the converted file
            if format_choice in ['PNG', 'JPG', 'WEBP', 'BMP', 'GIF']:
                await query.message.reply_photo(
                    photo=InputFile(io.BytesIO(result_bytes), filename=output_filename),
                    caption=f"✅ **Converted to {format_choice} successfully!**"
                )
            else:
                await query.message.reply_document(
                    document=InputFile(io.BytesIO(result_bytes), filename=output_filename),
                    caption=f"✅ **Converted to {format_choice} successfully!**",
                    parse_mode='Markdown'
                )
            
            # Update status message
            await query.edit_message_text(
                f"✅ **Conversion Complete!**\n\n"
                f"📁 **Format:** {format_choice}\n"
                f"📄 **Size:** {len(result_bytes) / 1024:.2f} KB\n"
                f"📅 **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
                "Send another image to continue! 🔄",
                parse_mode='Markdown'
            )
            
            # Clean up
            del user_data[user_id]
            
        except Exception as e:
            logger.error(f"Error converting image: {e}")
            await query.edit_message_text(
                f"❌ Failed to convert image to {format_choice}.\n"
                "Please try again with a different format or image."
            )

    async def convert_image(self, image_bytes: bytes, target_format: str, original_filename: str) -> tuple:
        """Convert image to target format."""
        try:
            # Open image
            image = Image.open(io.BytesIO(image_bytes))
            
            # Handle animated GIF
            is_animated = getattr(image, 'is_animated', False)
            
            # Convert to RGB for JPEG
            if target_format == 'JPG':
                if image.mode in ('RGBA', 'LA', 'P'):
                    # Create white background
                    background = Image.new('RGB', image.size, (255, 255, 255))
                    if image.mode == 'P':
                        image = image.convert('RGBA')
                    if image.mode == 'RGBA':
                        background.paste(image, mask=image.split()[3])
                    else:
                        background.paste(image)
                    image = background
                elif image.mode != 'RGB':
                    image = image.convert('RGB')
            
            # Handle ICO format
            elif target_format == 'ICO':
                # Resize to standard icon size (256x256)
                image = image.resize((256, 256), Image.Resampling.LANCZOS)
                # ICO supports multiple sizes, we'll use a standard size
            
            # Handle GIF with animation
            elif target_format == 'GIF' and is_animated:
                # Keep animation
                output_buffer = io.BytesIO()
                image.save(output_buffer, format='GIF', save_all=True, 
                          optimize=True, duration=image.info.get('duration', 100))
                output_buffer.seek(0)
                output_filename = f"converted_{original_filename.rsplit('.', 1)[0]}.gif"
                return output_buffer.read(), output_filename
            
            # Handle TIFF
            elif target_format == 'TIFF':
                output_buffer = io.BytesIO()
                image.save(output_buffer, format='TIFF', compression='tiff_lzw')
                output_buffer.seek(0)
                output_filename = f"converted_{original_filename.rsplit('.', 1)[0]}.tiff"
                return output_buffer.read(), output_filename
            
            # Handle PDF
            elif target_format == 'PDF':
                # Save as PDF (single page)
                output_buffer = io.BytesIO()
                # Convert RGB for PDF
                if image.mode in ('RGBA', 'LA'):
                    background = Image.new('RGB', image.size, (255, 255, 255))
                    if image.mode == 'RGBA':
                        background.paste(image, mask=image.split()[3])
                    else:
                        background.paste(image)
                    image = background
                elif image.mode != 'RGB':
                    image = image.convert('RGB')
                
                image.save(output_buffer, format='PDF', resolution=100.0)
                output_buffer.seek(0)
                output_filename = f"converted_{original_filename.rsplit('.', 1)[0]}.pdf"
                return output_buffer.read(), output_filename
            
            # Save with default settings
            output_buffer = io.BytesIO()
            # Determine save parameters
            save_params = {'format': target_format}
            
            # Quality for JPEG
            if target_format == 'JPEG':
                save_params['quality'] = 95
                save_params['optimize'] = True
            
            # Optimize for PNG
            elif target_format == 'PNG':
                save_params['optimize'] = True
                save_params['compress_level'] = 6
            
            # Save image
            image.save(output_buffer, **save_params)
            output_buffer.seek(0)
            
            # Generate output filename
            base_name = original_filename.rsplit('.', 1)[0]
            ext = target_format.lower()
            output_filename = f"converted_{base_name}.{ext}"
            
            return output_buffer.read(), output_filename
            
        except Exception as e:
            logger.error(f"Conversion error: {e}")
            raise e

    async def handle_back_button(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle back button."""
        query = update.callback_query
        await query.answer()
        
        keyboard = self.create_format_keyboard()
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        await query.edit_message_text(
            "📸 Choose your desired output format:",
            reply_markup=reply_markup
        )

    async def error_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle errors."""
        logger.error(f"Update {update} caused error {context.error}")
        
        try:
            if update and update.effective_message:
                await update.effective_message.reply_text(
                    "⚠️ An unexpected error occurred. Please try again later."
                )
        except Exception as e:
            logger.error(f"Error in error handler: {e}")

    def check_rate_limit(self, user_id: int) -> bool:
        """Simple rate limiting."""
        current_time = datetime.now().timestamp()
        if user_id in user_requests:
            if current_time - user_requests[user_id] < 60:  # 1 minute
                return False
        user_requests[user_id] = current_time
        return True

    async def run(self):
        """Start the bot."""
        logger.info("🚀 Starting Image Converter Bot...")
        logger.info(f"📱 Bot @imageconverter08bot is running!")
        logger.info(f"ℹ️ Supported formats: {', '.join(SUPPORTED_OUTPUT_FORMATS.keys())}")
        
        try:
            # Start polling (no webhook needed)
            await self.app.initialize()
            await self.app.start()
            await self.app.updater.start_polling()
            
            # Keep the bot running
            while True:
                await asyncio.sleep(1)
                
        except KeyboardInterrupt:
            logger.info("🛑 Bot stopped by user")
        except Exception as e:
            logger.error(f"❌ Fatal error: {e}")
        finally:
            await self.app.stop()

def main():
    """Main entry point."""
    try:
        bot = ImageConverterBot()
        asyncio.run(bot.run())
    except Exception as e:
        logger.error(f"Failed to start bot: {e}")
        raise

if __name__ == '__main__':
    main()
