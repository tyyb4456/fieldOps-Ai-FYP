import { useCallback } from 'react'

interface BlobImageProps {
  content: Blob
  alt: string
  className?: string
}

/** A picture from memory. Its address is freed again when the picture goes. */
export function BlobImage({ content, alt, className }: BlobImageProps) {
  const show = useCallback(
    (image: HTMLImageElement | null) => {
      if (!image) return
      const address = URL.createObjectURL(content)
      image.src = address
      return () => URL.revokeObjectURL(address)
    },
    [content],
  )
  return <img ref={show} alt={alt} className={className} />
}
